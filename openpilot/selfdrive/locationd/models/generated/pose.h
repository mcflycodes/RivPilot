#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_6685180041052863003);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_6581375254287717465);
void pose_H_mod_fun(double *state, double *out_7232364550086861046);
void pose_f_fun(double *state, double dt, double *out_1386775795828257695);
void pose_F_fun(double *state, double dt, double *out_199497328121039678);
void pose_h_4(double *state, double *unused, double *out_4886322307776152151);
void pose_H_4(double *state, double *unused, double *out_8430312031969759150);
void pose_h_10(double *state, double *unused, double *out_625095657283700024);
void pose_H_10(double *state, double *unused, double *out_5683253705031317127);
void pose_h_13(double *state, double *unused, double *out_7780495749097009920);
void pose_H_13(double *state, double *unused, double *out_4596556568667235126);
void pose_h_14(double *state, double *unused, double *out_4335336223069588002);
void pose_H_14(double *state, double *unused, double *out_5347523599674386854);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}