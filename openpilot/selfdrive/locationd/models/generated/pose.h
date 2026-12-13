#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_7427568380674083111);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_4239682945673382461);
void pose_H_mod_fun(double *state, double *out_422339979884935738);
void pose_f_fun(double *state, double dt, double *out_505535942216175106);
void pose_F_fun(double *state, double dt, double *out_3898775703065755064);
void pose_h_4(double *state, double *unused, double *out_5757694404171347634);
void pose_H_4(double *state, double *unused, double *out_1176500981939648345);
void pose_h_10(double *state, double *unused, double *out_7148837695165663694);
void pose_H_10(double *state, double *unused, double *out_7678000714288302137);
void pose_h_13(double *state, double *unused, double *out_5265435657692940402);
void pose_H_13(double *state, double *unused, double *out_8787132190256349274);
void pose_h_14(double *state, double *unused, double *out_7666279288325212098);
void pose_H_14(double *state, double *unused, double *out_1906287450355723951);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}