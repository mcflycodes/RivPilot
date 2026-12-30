#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_1930916094206653474);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_4239099405017023164);
void pose_H_mod_fun(double *state, double *out_2674579481494919993);
void pose_f_fun(double *state, double dt, double *out_4531956068230545920);
void pose_F_fun(double *state, double dt, double *out_8442554896767153927);
void pose_h_4(double *state, double *unused, double *out_4620273651401178320);
void pose_H_4(double *state, double *unused, double *out_1920418479440207386);
void pose_h_10(double *state, double *unused, double *out_5195646911226669932);
void pose_H_10(double *state, double *unused, double *out_3018951469707086557);
void pose_h_13(double *state, double *unused, double *out_6751569900790128468);
void pose_H_13(double *state, double *unused, double *out_1355816559758363282);
void pose_h_14(double *state, double *unused, double *out_7170009751961281046);
void pose_H_14(double *state, double *unused, double *out_5003206911735579682);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}