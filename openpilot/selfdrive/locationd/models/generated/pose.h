#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_3794781474565944767);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_1785526752181265949);
void pose_H_mod_fun(double *state, double *out_364563542344153911);
void pose_f_fun(double *state, double dt, double *out_8524661368086289470);
void pose_F_fun(double *state, double dt, double *out_8641605173645304551);
void pose_h_4(double *state, double *unused, double *out_7802382592024468099);
void pose_H_4(double *state, double *unused, double *out_3564973443445623935);
void pose_h_10(double *state, double *unused, double *out_7977735798628373704);
void pose_H_10(double *state, double *unused, double *out_43825889513204844);
void pose_h_13(double *state, double *unused, double *out_7781571764948341823);
void pose_H_13(double *state, double *unused, double *out_4045657764871076994);
void pose_h_14(double *state, double *unused, double *out_3902972318405678536);
void pose_H_14(double *state, double *unused, double *out_6647761875740996231);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}